from middlewared.service import Service, private


class PoolService(Service):

    @private
    async def format_disks(self, job, disks, base_percentage=0, upper_percentage=100):
        """
        Format all disks, putting all ZFS partitions created into their respective vdevs.
        """
        sizes = {disk: config.get('size') for disk, config in disks.items()}
        paths = await self.call2(self.s.zpool.format_disks, job, sizes, base_percentage, upper_percentage)
        for disk, config in disks.items():
            config['vdev'].append(paths[disk])
